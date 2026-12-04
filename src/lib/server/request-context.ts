import { AsyncLocalStorage } from 'node:async_hooks';

export type EngineUnavailableVerificationReason = 'unreachable' | 'service_auth_mismatch';

export type EngineVerificationOutcome =
	| 'not_called'
	| 'authenticated'
	| 'unauthenticated'
	| 'profile_mismatch'
	| 'must_change_password'
	| 'unavailable';

export type EngineVerificationTracker = {
	outcome: EngineVerificationOutcome;
	unavailableReason?: EngineUnavailableVerificationReason;
};

export type RequestContext = {
	sessionToken?: string;
	clientIp?: string;
	clientLabel?: string;
	expectedProfileId?: string;
	verification?: EngineVerificationTracker;
};
const requestContext = new AsyncLocalStorage<RequestContext>();
const formDataByRequest = new WeakMap<Request, Promise<FormData>>();

export const DEFAULT_CLIENT_LABEL = 'Web browser';

const EREADER_PATTERNS: ReadonlyArray< readonly [RegExp, string] > = [
	[/\bKobo\b/i, 'Kobo e-reader'],
	[/\b(?:Kindle|Silk|KF[A-Z]{2,})\b/i, 'Kindle'],
	[/\bPocketBook\b/i, 'PocketBook e-reader'],
	[/\bTolino\b/i, 'Tolino e-reader'],
	[/\b(?:BOOX|Onyx)\b/i, 'Boox e-reader'],
	[/\b(?:Ebook|eReader)\b/i, 'e-Reader']
];

const BROWSER_PATTERNS: ReadonlyArray< readonly [RegExp, string] > = [
	[/\b(?:Edg|EdgiOS|EdgA|Edge)\//i, 'Edge'],
	[/\b(?:OPR|Opera)\//i, 'Opera'],
	[/\bVivaldi\//i, 'Vivaldi'],
	[/\bSamsungBrowser\//i, 'Samsung Internet'],
	[/\b(?:Firefox|FxiOS)\//i, 'Firefox'],
	[/\b(?:CriOS|Chrome|Chromium)\//i, 'Chrome'],
	[/\bSafari\//i, 'Safari']
];

const PLATFORM_PATTERNS: ReadonlyArray< readonly [RegExp, string] > = [
	[/\b(?:iPhone|iPod)\b/i, 'iPhone'],
	[/\biPad\b/i, 'iPad'],
	[/\bAndroid\b/i, 'Android'],
	[/\bCrOS\b/i, 'ChromeOS'],
	[/\b(?:Macintosh|Mac OS X)\b/i, 'macOS'],
	[/\bWindows\b/i, 'Windows'],
	[/\bLinux\b/i, 'Linux']
];

export const ALLOWED_CLIENT_LABELS: ReadonlySet<string> = new Set([
	DEFAULT_CLIENT_LABEL,
	...EREADER_PATTERNS.map(([, label]) => label),
	...BROWSER_PATTERNS.map(([, browser]) => browser),
	...PLATFORM_PATTERNS.map(([, platform]) => `Browser on ${platform}`),
	...BROWSER_PATTERNS.flatMap(([, browser]) =>
		PLATFORM_PATTERNS.map(([, platform]) => `${browser} on ${platform}`)
	)
]);

const CANONICAL_CLIENT_LABELS = new Map<string, string>(
	[...ALLOWED_CLIENT_LABELS].map((label) => [label, label])
);

export function normalizeClientLabel(value: string | null | undefined): string {
	if (!value) return DEFAULT_CLIENT_LABEL;
	return CANONICAL_CLIENT_LABELS.get(value.trim()) ?? DEFAULT_CLIENT_LABEL;
}

export function parseClientLabel(userAgent: string | null | undefined): string {
	if (!userAgent) return DEFAULT_CLIENT_LABEL;
	const direct = CANONICAL_CLIENT_LABELS.get(userAgent.trim());
	if (direct) return direct;
	const bounded = userAgent.slice(0, 512);
	for (const [pattern, label] of EREADER_PATTERNS) {
		if (pattern.test(bounded)) return label;
	}
	let browser = '';
	for (const [pattern, candidate] of BROWSER_PATTERNS) {
		if (pattern.test(bounded)) {
			browser = candidate;
			break;
		}
	}
	let platform = '';
	for (const [pattern, candidate] of PLATFORM_PATTERNS) {
		if (pattern.test(bounded)) {
			platform = candidate;
			break;
		}
	}
	if (browser && platform) {
		return CANONICAL_CLIENT_LABELS.get(`${browser} on ${platform}`) ?? DEFAULT_CLIENT_LABEL;
	}
	if (browser) return CANONICAL_CLIENT_LABELS.get(browser) ?? DEFAULT_CLIENT_LABEL;
	if (platform) {
		return CANONICAL_CLIENT_LABELS.get(`Browser on ${platform}`) ?? DEFAULT_CLIENT_LABEL;
	}
	return DEFAULT_CLIENT_LABEL;
}

export function resolveClientLabel(event: {
	request?: { headers?: { get?: (name: string) => string | null } };
}): string | undefined {
	if (typeof event.request?.headers?.get !== 'function') return undefined;
	const raw = event.request.headers.get('user-agent');
	return parseClientLabel(raw);
}

type SocketPlatform = {
	req?: {
		socket?: { remoteAddress?: string };
		connection?: { remoteAddress?: string; socket?: { remoteAddress?: string } };
	};
};

let warnedAddressHeaderFallback = false;

export function resetClientAddressFallbackWarning(): void {
	warnedAddressHeaderFallback = false;
}

function warnMissingAddressHeaderOnce(): void {
	if (warnedAddressHeaderFallback) return;
	warnedAddressHeaderFallback = true;
	console.warn(
		'[bookward] Configured ADDRESS_HEADER could not resolve a client IP on an incoming request; falling back to socket remoteAddress (further occurrences suppressed).'
	);
}

export function resolveClientAddress(event: {
	getClientAddress?: () => string;
	platform?: unknown;
}): string | undefined {
	if (typeof event.getClientAddress === 'function') {
		try {
			const address = event.getClientAddress()?.trim();
			if (address) return address;
			if (process.env.ADDRESS_HEADER?.trim()) {
				warnMissingAddressHeaderOnce();
			}
		} catch (error) {
			// Fall back to the underlying socket address when a configured proxy header
			// is absent on a local request (such as a health check or direct connection),
			// logging a single warning so proxy misconfigurations do not fail silently.
			if (
				process.env.ADDRESS_HEADER?.trim() ||
				(error instanceof Error && /ADDRESS_HEADER|XFF_DEPTH/i.test(error.message))
			) {
				warnMissingAddressHeaderOnce();
			}
		}
	}
	const req = (event.platform as SocketPlatform | undefined)?.req;
	const fallback =
		req?.socket?.remoteAddress ||
		req?.connection?.remoteAddress ||
		req?.connection?.socket?.remoteAddress;
	return fallback?.trim() || undefined;
}

export function withRequestContext<T>(context: RequestContext, callback: () => T): T {
	const parent = requestContext.getStore();
	return requestContext.run({ ...parent, ...context }, callback);
}

export function withSessionToken<T>(
	sessionToken: string | undefined,
	callback: () => T,
	clientIp?: string,
	clientLabel?: string
): T {
	const parent = requestContext.getStore();
	return requestContext.run(
		{
			sessionToken,
			clientIp: clientIp !== undefined ? clientIp : parent?.clientIp,
			clientLabel: clientLabel !== undefined ? clientLabel : parent?.clientLabel,
			expectedProfileId: parent?.expectedProfileId,
			verification: parent?.verification
		},
		callback
	);
}

export function currentSessionToken(): string | undefined {
	return requestContext.getStore()?.sessionToken;
}

export function setCurrentSessionToken(sessionToken: string | undefined): void {
	const store = requestContext.getStore();
	if (store) {
		store.sessionToken = sessionToken;
	}
}

export function currentClientIp(): string | undefined {
	return requestContext.getStore()?.clientIp;
}

export function currentClientLabel(): string | undefined {
	return requestContext.getStore()?.clientLabel;
}

export function requestFormData(request: Request): Promise<FormData> {
	let cached = formDataByRequest.get(request);
	if (!cached) {
		const parse = request.formData.bind(request);
		cached = parse();
		formDataByRequest.set(request, cached);
		Object.defineProperty(request, 'formData', {
			configurable: true,
			value: () => cached!
		});
	}
	return cached;
}

export function hasCachedFormData(request: Request): boolean {
	return formDataByRequest.has(request);
}

export function currentExpectedProfileId(): string | undefined {
	return requestContext.getStore()?.expectedProfileId;
}

export function currentEngineVerification(): EngineVerificationOutcome {
	return requestContext.getStore()?.verification?.outcome ?? 'not_called';
}

export function currentEngineUnavailableReason(): EngineUnavailableVerificationReason | undefined {
	return requestContext.getStore()?.verification?.unavailableReason;
}

export function recordEngineVerification(
	outcome: Exclude<EngineVerificationOutcome, 'not_called'>,
	unavailableReason?: EngineUnavailableVerificationReason
): void {
	const tracker = requestContext.getStore()?.verification;
	if (!tracker) return;
	const previous = tracker.outcome;
	if (
		previous === 'unauthenticated' ||
		previous === 'profile_mismatch' ||
		previous === 'must_change_password'
	) {
		return;
	}
	if (previous === 'authenticated' && outcome === 'unavailable') {
		return;
	}
	tracker.outcome = outcome;
	if (outcome === 'unavailable') {
		if (
			unavailableReason === 'service_auth_mismatch' ||
			tracker.unavailableReason !== 'service_auth_mismatch'
		) {
			tracker.unavailableReason = unavailableReason ?? 'unreachable';
		}
	} else {
		tracker.unavailableReason = undefined;
	}
}
