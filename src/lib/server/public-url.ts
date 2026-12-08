export type PublicOriginInfo = {
	origin: string;
	configured: boolean;
	isLocalhost: boolean;
};

export type ShareableSetupLink = {
	url: string;
	origin: string;
	isLocalhost: boolean;
};

export function isLoopbackHostname(hostname: string): boolean {
	const normalized = hostname.trim().toLowerCase().replace(/^\[|\]$/g, '');
	if (!normalized) return false;
	if (
		normalized === 'localhost' ||
		normalized.endsWith('.localhost') ||
		normalized === '::1' ||
		normalized === '0.0.0.0' ||
		normalized === '0:0:0:0:0:0:0:1'
	) {
		return true;
	}
	return /^127(?:\.\d{1,3}){3}$/.test(normalized);
}

export function resolvePublicOrigin(
	requestUrl: URL,
	runtimeEnv: NodeJS.ProcessEnv = process.env
): PublicOriginInfo {
	const raw = runtimeEnv.AFTERWORD_PUBLIC_URL?.trim() || '';
	if (raw) {
		try {
			const parsed = new URL(raw);
			if (parsed.protocol === 'http:' || parsed.protocol === 'https:') {
				return {
					origin: parsed.origin,
					configured: true,
					isLocalhost: isLoopbackHostname(parsed.hostname)
				};
			}
		} catch {
			// Fall back to request origin if AFTERWORD_PUBLIC_URL is malformed.
		}
	}
	return {
		origin: requestUrl.origin,
		configured: false,
		isLocalhost: isLoopbackHostname(requestUrl.hostname)
	};
}

export function buildSetupLinkUrl(
	token: string,
	requestUrl: URL,
	runtimeEnv: NodeJS.ProcessEnv = process.env
): ShareableSetupLink {
	const resolved = resolvePublicOrigin(requestUrl, runtimeEnv);
	return {
		url: `${resolved.origin}/setup-password/${encodeURIComponent(token)}`,
		origin: resolved.origin,
		isLocalhost: resolved.isLocalhost
	};
}
