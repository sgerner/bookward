import { spawn, type ChildProcess, type StdioOptions } from 'node:child_process';
import {
	accessSync,
	constants,
	existsSync,
	mkdtempSync,
	readdirSync,
	rmSync,
	statSync,
} from 'node:fs';
import { rm } from 'node:fs/promises';
import { homedir, tmpdir } from 'node:os';
import { delimiter, join } from 'node:path';

const FIXED_OS_CHROME_PATHS = [
	'/usr/bin/google-chrome',
	'/usr/bin/google-chrome-stable',
	'/usr/bin/chromium',
	'/usr/bin/chromium-browser',
	'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
	'/Applications/Chromium.app/Contents/MacOS/Chromium',
] as const;

const PATH_CHROME_BINARIES = [
	'google-chrome',
	'google-chrome-stable',
	'chromium',
	'chromium-browser',
	'chrome',
	'chrome-headless-shell',
] as const;

const PLAYWRIGHT_CHROMIUM_SUBPATHS = [
	'chrome-linux64/chrome',
	'chrome-linux/chrome',
	'chrome-mac-arm64/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing',
	'chrome-mac-x64/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing',
	'chrome-mac/Chromium.app/Contents/MacOS/Chromium',
] as const;

const PLAYWRIGHT_HEADLESS_SHELL_SUBPATHS = [
	'chrome-headless-shell-linux64/chrome-headless-shell',
	'chrome-headless-shell-linux/chrome-headless-shell',
	'chrome-headless-shell-mac-arm64/chrome-headless-shell',
	'chrome-headless-shell-mac-x64/chrome-headless-shell',
] as const;

export const HEADLESS_CHROME_ISOLATION_ENV = {
	DBUS_SESSION_BUS_ADDRESS: '/dev/null',
	DBUS_SYSTEM_BUS_ADDRESS: '/dev/null',
} as const;

export const HEADLESS_CHROME_ISOLATION_ARGS = [
	'--no-sandbox',
	'--disable-gpu',
	'--disable-dev-shm-usage',
	'--no-first-run',
	'--no-default-browser-check',
	'--password-store=basic',
	'--use-mock-keychain',
] as const;

function isRegularFile(candidate: string): boolean {
	try {
		return existsSync(candidate) && statSync(candidate).isFile();
	} catch {
		return false;
	}
}

function isExecutableFile(candidate: string): boolean {
	try {
		if (!isRegularFile(candidate)) return false;
		accessSync(candidate, constants.X_OK);
		return true;
	} catch {
		return false;
	}
}

export interface ChromeDiscoveryOptions {
	env?: NodeJS.ProcessEnv;
	fixedPaths?: readonly string[];
	playwrightRoots?: readonly string[];
}

function getPlaywrightRoots(options: ChromeDiscoveryOptions, env: NodeJS.ProcessEnv): string[] {
	if (options.playwrightRoots) {
		return [...options.playwrightRoots];
	}
	const configured = env.PLAYWRIGHT_BROWSERS_PATH?.trim();
	if (configured && configured !== '0') {
		return [configured];
	}
	const home = env.HOME?.trim() || homedir();
	return [
		join(home, '.cache/ms-playwright'),
		join(home, 'Library/Caches/ms-playwright'),
	];
}

function findPlaywrightChrome(playwrightRoots: readonly string[]): string | null {
	for (const pwRoot of playwrightRoots) {
		if (!existsSync(pwRoot)) continue;
		let entries: string[];
		try {
			entries = readdirSync(pwRoot);
		} catch {
			continue;
		}

		const chromiumDirs = entries
			.filter((name) => name.startsWith('chromium-'))
			.sort()
			.reverse();
		for (const dir of chromiumDirs) {
			for (const subpath of PLAYWRIGHT_CHROMIUM_SUBPATHS) {
				const candidate = join(pwRoot, dir, subpath);
				if (isExecutableFile(candidate)) return candidate;
			}
		}

		const headlessShellDirs = entries
			.filter((name) => name.startsWith('chromium_headless_shell-'))
			.sort()
			.reverse();
		for (const dir of headlessShellDirs) {
			for (const subpath of PLAYWRIGHT_HEADLESS_SHELL_SUBPATHS) {
				const candidate = join(pwRoot, dir, subpath);
				if (isExecutableFile(candidate)) return candidate;
			}
		}
	}
	return null;
}

export function findChromeBinary(options: ChromeDiscoveryOptions = {}): string | null {
	const env = options.env ?? process.env;
	const configuredBin = env.CHROME_BIN?.trim();
	if (configuredBin) {
		if (isRegularFile(configuredBin)) {
			return configuredBin;
		}
		throw new Error(
			`CHROME_BIN points to a missing Chrome/Chromium binary: ${configuredBin}`,
		);
	}

	const fixedPaths = options.fixedPaths ?? FIXED_OS_CHROME_PATHS;
	for (const candidate of fixedPaths) {
		if (isExecutableFile(candidate)) {
			return candidate;
		}
	}

	const pathEntries = (env.PATH ?? '')
		.split(delimiter)
		.map((entry) => entry.trim())
		.filter(Boolean);
	for (const binName of PATH_CHROME_BINARIES) {
		for (const dir of pathEntries) {
			const candidate = join(dir, binName);
			if (isExecutableFile(candidate)) {
				return candidate;
			}
		}
	}

	const playwrightMatch = findPlaywrightChrome(getPlaywrightRoots(options, env));
	if (playwrightMatch) {
		return playwrightMatch;
	}

	if (env.CI === 'true') {
		throw new Error(
			'No Chrome/Chromium binary found in CI (checked CHROME_BIN, fixed OS paths, PATH, and ~/.cache/ms-playwright)',
		);
	}

	return null;
}

export function resolveChromeBinary(options: ChromeDiscoveryOptions = {}): string {
	const found = findChromeBinary(options);
	if (found) return found;
	throw new Error(
		'No Chrome/Chromium binary found (checked CHROME_BIN, fixed OS paths, PATH, and ~/.cache/ms-playwright)',
	);
}

export function buildHeadlessChromeEnv(
	baseEnv: NodeJS.ProcessEnv = process.env,
): NodeJS.ProcessEnv {
	return {
		...baseEnv,
		...HEADLESS_CHROME_ISOLATION_ENV,
	};
}

export interface IsolatedChromeProcess {
	proc: ChildProcess;
	userDataDir: string;
	close: () => Promise<void>;
}

export function spawnIsolatedChrome(options: {
	binary?: string;
	args: readonly string[];
	stdio: StdioOptions;
	profilePrefix?: string;
	env?: NodeJS.ProcessEnv;
}): IsolatedChromeProcess {
	const binary = options.binary ?? resolveChromeBinary({ env: options.env });
	const userDataDir = mkdtempSync(
		join(tmpdir(), options.profilePrefix ?? 'bookward-chrome-'),
	);
	let proc: ChildProcess;
	try {
		proc = spawn(
			binary,
			[
				...HEADLESS_CHROME_ISOLATION_ARGS,
				`--user-data-dir=${userDataDir}`,
				...options.args,
			],
			{
				stdio: options.stdio,
				env: buildHeadlessChromeEnv(options.env),
			},
		);
	} catch (err) {
		rmSync(userDataDir, { recursive: true, force: true });
		throw err;
	}

	if (proc.stderr) {
		proc.stderr.on('error', () => {});
		proc.stderr.resume();
	}

	let terminated = proc.exitCode !== null || proc.signalCode !== null;
	proc.once('exit', () => {
		terminated = true;
	});
	proc.once('error', () => {
		terminated = true;
	});

	let closePromise: Promise<void> | null = null;
	const close = (): Promise<void> => {
		if (closePromise) return closePromise;
		closePromise = (async () => {
			try {
				if (!terminated && proc.pid !== undefined && proc.exitCode === null && proc.signalCode === null) {
					proc.kill('SIGTERM');
					await new Promise<void>((resolveExit) => {
						const killTimer = setTimeout(() => {
							if (!terminated && proc.exitCode === null && proc.signalCode === null) {
								try {
									proc.kill('SIGKILL');
								} catch {
									// Ignore ESRCH if process just exited.
								}
							}
							const forceTimer = setTimeout(resolveExit, 250);
							proc.once('exit', () => {
								clearTimeout(forceTimer);
								resolveExit();
							});
						}, 1000);
						proc.once('exit', () => {
							clearTimeout(killTimer);
							resolveExit();
						});
					});
				}
			} finally {
				await rm(userDataDir, {
					recursive: true,
					force: true,
					maxRetries: 10,
					retryDelay: 50,
				});
			}
		})();
		return closePromise;
	};

	return { proc, userDataDir, close };
}
